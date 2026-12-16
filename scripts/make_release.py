"""Build the PUBLIC release package of the challenge into ``release/public/`` (git-ignored).

Usage: python -m scripts.make_release [--root .] [--out release/public] [--force]

Only the files in ``PUBLIC_FILES`` are ever copied (an explicit whitelist, not a directory walk), and the
finished package is checked to contain exactly the expected files. Nothing from ``secret/``, ``data/real/``,
the hand-made, stress or test sets can get in: sources outside the whitelist are refused, and a leak guard
compares the public queries and targets with the hidden test key when ``secret/test/key.jsonl`` exists.

Output is deterministic (no timestamps): a rebuild gives byte-identical files and the same ``SHA256SUMS``.
If ``secret/test/input/gazetteer/`` exists, ``gazetteer.ttl`` is copied there too, so that the test input has
the jsonl and the ttl that Predlog.md section 2 promises.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

PUBLIC_FILES: tuple[tuple[str, str], ...] = (  # (source relative to the repository root, name in the package)
    ("data/processed/gazetteer.jsonl", "gazetteer/gazetteer.jsonl"),
    ("data/processed/gazetteer.ttl", "gazetteer/gazetteer.ttl"),
    ("data/queries/train.jsonl", "train.jsonl"),
    ("data/queries/train_key.jsonl", "train_key.jsonl"),
    ("data/queries/dev.jsonl", "dev.jsonl"),
    ("data/queries/dev_key.jsonl", "dev_key.jsonl"),
)
METADATA_SOURCE = "data/metadata.ttl"
GENERATED_FILES: tuple[str, ...] = ("metadata.ttl", "NOTICE.txt", "README.md", "SHA256SUMS")
# name in the package -> local name of its dcat:Distribution in metadata.ttl
DISTRIBUTIONS: dict[str, str] = {
    "gazetteer/gazetteer.jsonl": "gazetteer-jsonl",
    "gazetteer/gazetteer.ttl": "gazetteer-ttl",
    "train.jsonl": "train-jsonl",
    "train_key.jsonl": "train-key-jsonl",
    "dev.jsonl": "dev-jsonl",
    "dev_key.jsonl": "dev-key-jsonl",
}
# a source path containing one of these parts is never published, whatever the whitelist says
FORBIDDEN_PARTS = frozenset(
    {"secret", "real", "test", "handmade", "stress", "missnum", "missnum_train", "tuning"}
)
SECRET_KEY = "secret/test/key.jsonl"
SECRET_QUERIES = ("secret/test/input/queries.jsonl", "secret/test/queries.jsonl")
SECRET_GAZETTEER_DIR = "secret/test/input/gazetteer"
DEFAULT_OUT = "release/public"
MAX_REPORTED = 5


class ReleaseError(RuntimeError):
    """The release must not be built (leak, bad source, unexpected file)."""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def whitelisted_sources(root: Path) -> dict[Path, str]:
    """Resolved source path -> package name, for the data files and the metadata template."""
    out = {(root / src).resolve(): dst for src, dst in PUBLIC_FILES}
    out[(root / METADATA_SOURCE).resolve()] = "metadata.ttl"
    return out


def check_source(root: Path, src: Path) -> None:
    """Refuse a source that is not whitelisted or lies under a forbidden directory/name."""
    resolved = src.resolve()
    if resolved not in whitelisted_sources(root):
        raise ReleaseError(f"{src} is not on the release whitelist")
    rel = resolved.relative_to(root.resolve())
    bad = FORBIDDEN_PARTS.intersection(p.lower() for p in rel.parts[:-1]) | {
        w for w in FORBIDDEN_PARTS if rel.stem.lower().startswith(w)
    }
    if bad:
        raise ReleaseError(f"{rel.as_posix()} lies under a forbidden location ({sorted(bad)})")


def check_expected_content(out: Path, expected: set[str]) -> None:
    """The package must hold exactly the expected files (no extras, none missing)."""
    found = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    if found != expected:
        raise ReleaseError(
            f"package content differs from the whitelist: extra {sorted(found - expected)}, "
            f"missing {sorted(expected - found)}"
        )


def _rows(path: Path) -> list[dict]:
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def _norm_text(text: str) -> str:
    return " ".join(str(text).split()).casefold()


def leak_guard(root: Path, public: dict[str, Path]) -> list[str]:
    """Problems found when the public queries or targets match the hidden test; empty list if none.

    Reads ``secret/test/key.jsonl`` (target ``osm_id`` per test query) and, when present, the test queries
    (``text``). Reports only counts and ids of PUBLIC rows, never anything from the test set.
    A missing key means there is nothing to compare with (the caller prints that).
    """
    key_path = root / SECRET_KEY
    if not key_path.is_file():
        return []
    key_rows = _rows(key_path)
    test_targets = {str(r["osm_id"]) for r in key_rows if r.get("osm_id")}
    test_texts = {_norm_text(r["text"]) for r in key_rows if isinstance(r.get("text"), str)}
    for rel in SECRET_QUERIES:
        qp = root / rel
        if qp.is_file():
            test_texts.update(_norm_text(r["text"]) for r in _rows(qp) if isinstance(r.get("text"), str))
    problems: list[str] = []
    for name in ("train_key.jsonl", "dev_key.jsonl"):
        hits = [str(r.get("id")) for r in _rows(public[name]) if str(r.get("osm_id")) in test_targets]
        if hits:
            problems.append(
                f"{name}: {len(hits)} public target(s) are test targets, e.g. ids {hits[:MAX_REPORTED]}"
            )
    for name in ("train.jsonl", "dev.jsonl"):
        hits = [str(r.get("id")) for r in _rows(public[name]) if _norm_text(r.get("text", "")) in test_texts]
        if hits:
            problems.append(
                f"{name}: {len(hits)} public text(s) equal a test query, e.g. ids {hits[:MAX_REPORTED]}"
            )
    return problems


def inject_facts(template: str, facts: dict[str, tuple[int, str]]) -> str:
    """Replace each ``# @@FACTS:<file>@@`` line with dcat:byteSize + spdx:checksum and append the checksums.

    ``facts``: package name -> (byte size, sha256). Every marker must be known and every file must have one.
    """
    lines = template.split("\n")
    seen: set[str] = set()
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith("# @@FACTS:") and s.endswith("@@"):
            name = s[len("# @@FACTS:") : -2]
            if name not in facts or name not in DISTRIBUTIONS:
                raise ReleaseError(f"metadata marker for unknown file {name}")
            size, _ = facts[name]
            dist = DISTRIBUTIONS[name]
            indent = line[: len(line) - len(line.lstrip())]
            lines[i] = (
                f'{indent}dcat:byteSize "{size}"^^xsd:decimal ;\n{indent}spdx:checksum meta:{dist}-checksum ;'
            )
            seen.add(name)
    if seen != set(facts):
        raise ReleaseError(f"metadata template has no marker for {sorted(set(facts) - seen)}")
    tail = [
        "",
        "# SHA-256 checksums of the published files (filled in by scripts/make_release.py)",
    ]
    for name in sorted(facts):
        tail += [
            f"meta:{DISTRIBUTIONS[name]}-checksum a spdx:Checksum ;",
            "    spdx:algorithm spdx:checksumAlgorithm_sha256 ;",
            f'    spdx:checksumValue "{facts[name][1]}"^^xsd:hexBinary .',
        ]
    return "\n".join(lines).rstrip("\n") + "\n" + "\n".join(tail) + "\n"


NOTICE = """\
(c) OpenStreetMap contributors

The gazetteer (gazetteer/gazetteer.jsonl, gazetteer/gazetteer.ttl), the queries (train.jsonl, dev.jsonl)
and the answer keys (train_key.jsonl, dev_key.jsonl) are derived from OpenStreetMap data and are published
under the Open Database License (ODbL) 1.0: https://opendatacommons.org/licenses/odbl/1-0/

Source: Geofabrik extract macedonia-261212.osm.pbf (OpenStreetMap data of 2026-12-12T21:21:21Z),
SHA-256 6e1bcea4fc2f0cce0d398f02fd0c62a4e8f6fce3a5a5748ef594e10681c41a78.
OpenStreetMap copyright and licence: https://www.openstreetmap.org/copyright

In short (not a substitute for the licence text): you may copy, distribute and adapt the data, provided that
you attribute it ("(c) OpenStreetMap contributors"), keep derived databases under the ODbL (share-alike), and
keep the data open. The full legal text is at the link above.

Македонски: податоците се изведени од OpenStreetMap, (c) учесниците во OpenStreetMap, и се објавуваат под
лиценцата ODbL 1.0 (https://opendatacommons.org/licenses/odbl/1-0/): со наведување на изворот и со иста
лиценца за изведените бази.
"""


def _count(path: Path) -> int:
    with open(path, encoding="utf-8") as fh:
        return sum(1 for line in fh if line.strip())


def _ktypes(path: Path) -> dict[str, int]:
    return dict(sorted(Counter(r.get("ktype") for r in _rows(path)).items()))


def render_readme(stats: dict[str, object]) -> str:
    """README for the other teams: Macedonian first, then a short English version. No timestamps."""
    n_gaz, n_train, n_dev = stats["gazetteer"], stats["train"], stats["dev"]
    kt_train, kt_dev = stats["ktypes_train"], stats["ktypes_dev"]
    return f"""\
# Најди ја адресата: јавен пакет / Find the address: public package

(c) OpenStreetMap contributors, ODbL 1.0. Видете `NOTICE.txt`. / See `NOTICE.txt`.

## Македонски

### Задача
Дадена е адреса напишана слободно (кирилица, латиница, кратенки, грешки, стари називи, албански, „бб“ со ориентир).
Решението ја враќа нејзината локација (`lat`, `lon`) во Град Скопје (10 општини). Решението мора да избере објект од
газетирот; секое барање е изведено од еден реален OSM-објект, а тој објект е точниот одговор.

### Датотеки
| Датотека | Содржина |
|---|---|
| `gazetteer/gazetteer.jsonl` | газетир, {n_gaz:,} записи (еден JSON по ред) |
| `gazetteer/gazetteer.ttl` | истиот газетир како RDF (Turtle) со целата геометрија како GeoSPARQL WKT |
| `train.jsonl`, `train_key.jsonl` | {n_train:,} тренинг-барања и клуч за оценување |
| `dev.jsonl`, `dev_key.jsonl` | {n_dev:,} развојни барања (други целни објекти) и клуч; општината Гази Баба е само овде |
| `metadata.ttl` | DCAT-AP 3.0 метаподатоци (големини и SHA-256 на секоја датотека) |
| `NOTICE.txt` | лиценца и извор |
| `SHA256SUMS` | проверка на датотеките (`sha256sum -c SHA256SUMS`) |

Тест-множеството не е објавено. Правилата на генераторот се јавни, па можете да создадете повеќе тренинг-барања од
газетирот. Тестот има генерирани барања, една или две општини што ги нема во тренингот и мало реално подмножество.

### Формат на влез и излез
Влез: `/input/queries.jsonl`, едно барање по ред, и `/input/gazetteer/` (`gazetteer.jsonl`, `gazetteer.ttl`):

```json
{{"id": "q00017", "text": "ул. Партизанска бб, до Рамстор, Скопје"}}
```

Излез: `/output/predictions.jsonl`, точно еден ред за секој `id`; редот без важечки координати, или недостасувачки ред, носи 0 поени:

```json
{{"id": "q00017", "lat": 42.00123, "lon": 21.41876}}
```

Може да се додаде `"osm_id": "node/123456"` (за анализа, не се бодува).
Клучот (`*_key.jsonl`) има за секој `id`: `lat`, `lon`, `osm_id` на целта, `ktype` (К1-К7), `edits` (применети измени),
`municipality`, `settlement`, `slice`.

### Шема на газетирот (`gazetteer.jsonl`)
```json
{{"osm_id": "way/987654", "kind": "address",
 "names": {{"name": "Партизански одреди 15", "name:sq": null, "name:en": null, "old_name": null, "alt_name": null}},
 "street": "Партизански одреди", "housenumber": "15", "postcode": "1000",
 "settlement": "Скопје", "municipality": "Карпош",
 "lat": 42.00402, "lon": 21.40801, "tags": {{"building": "yes"}}}}
```
`kind` е `address`, `poi`, `street` или `place`. Куќниот број е текст (`"15"`, `"15а"`, `"15/2"`, `"бб"`), никогаш број.
`lat`/`lon` е централна точка (кај улиците и зградите: просек од јазлите). `tags` ги содржи сите оригинални OSM-ознаки;
кај улиците `members` ги листа OSM-патиштата споени во еден запис. Хиерархија: општина, населено место, улица, објект.

`gazetteer.ttl` го користи речникот `https://r1.example.org/gazetteer#` (`gz:`): класи `gz:Address`, `gz:POI`,
`gz:StreetSegment`, `gz:Place`, `gz:Street`, `gz:Municipality`, `gz:Settlement`; врски `gz:inMunicipality`,
`gz:inSettlement`, `gz:onStreet`, `gz:segmentOf`; точката е `geo:hasGeometry/geo:asWKT` (POINT), а целата геометрија
е `gz:fullGeometry/geo:asWKT` (POINT, LINESTRING, POLYGON, MULTILINESTRING, MULTIPOLYGON). Оригиналните `tags` се само во
`jsonl`. Доменот `r1.example.org` е привремен.

### Видови барања (К1-К7)
| Вид | Опис | Тренинг | Развој |
|---|---|---|---|
| К1 | целосна адреса: улица, број, место | {kt_train.get("K1")} | {kt_dev.get("K1")} |
| К2 | грешки, кратенки, изоставен дел | {kt_train.get("K2")} | {kt_dev.get("K2")} |
| К3 | латиница (официјална или без дијакритици) | {kt_train.get("K3")} | {kt_dev.get("K3")} |
| К4 | стар назив на улица (`old_name`), мал вид | {kt_train.get("K4")} | {kt_dev.get("K4")} |
| К5 | „бб“ + ориентир (до/кај/спроти/зад X, на најмногу 150 m) | {kt_train.get("K5")} | {kt_dev.get("K5")} |
| К6 | име на објект + место | {kt_train.get("K6")} | {kt_dev.get("K6")} |
| К7 | албански (`name:sq`, `Rr.`, `nr.`, `Shkup`), мал вид | {kt_train.get("K7")} | {kt_dev.get("K7")} |

Двосмислени барања (два објекта на повеќе од 200 m) се отфрлени. Видот и измените се само во клучот, никогаш во влезот.

### Метрика
За секое барање, `d` е Haversine растојание (m) меѓу предвидената и точната точка:
`s = 1` за `d <= 50`; `s = 1 - (d - 50) / 950` за `50 < d < 1000`; `s = 0` за `d >= 1000`. Резултат = просекот од `s`.
Покрај тоа: Acc@100 m, Acc@500 m, медијана на `d`, по вид К1-К7.

Решен пример: за „Partizanski odredi 15, Karpos“ точниот одговор се координатите на OSM-објектот
*Партизански одреди 15, Карпош*. Предвидување на 80 m од него дава `1 - 30/950 = 0,968`; центар на Карпош на 1,4 km дава 0.

### Docker
```bash
docker run --rm --network none --cpus 4 --memory 16g \\
  -v <тест>/input:/input:ro -v <излез>:/output <тим>/r1-solution
```
4 јадра, 16 GB RAM, без GPU, без мрежа; најмногу 1 час за ~2.000 барања; слика до 15 GB со сите модели внатре.
Газетирот во `/input/gazetteer/` е истата верзија како овде; индексирајте го при стартување.

## English (short)

**Task.** Given a free-text Macedonian address or POI query (Cyrillic, Latin, abbreviations, typos, old street names,
Albanian, "bb" with a landmark), return `(lat, lon)` inside the City of Skopje (10 municipalities). Each query was
generated from one real OSM object, which is the answer.

**Files.** `gazetteer/gazetteer.jsonl` ({n_gaz:,} records) and `gazetteer/gazetteer.ttl` (same records as RDF with full
GeoSPARQL WKT geometry); `train.jsonl` / `train_key.jsonl` ({n_train:,} queries); `dev.jsonl` / `dev_key.jsonl`
({n_dev:,} queries, other targets, municipality Gazi Baba held out of training); `metadata.ttl` (DCAT-AP 3.0 with byte sizes
and SHA-256); `NOTICE.txt`; `SHA256SUMS`. The test set is hidden.

**I/O.** Read `/input/queries.jsonl` (`{{"id", "text"}}` per line) and `/input/gazetteer/`; write exactly one line per id to
`/output/predictions.jsonl` (`{{"id", "lat", "lon"}}`, optional `osm_id`). A missing or invalid line scores 0.
House numbers are strings, never integers. `tags` in the jsonl keeps every original OSM tag.

**Metric.** `s = 1` if `d <= 50 m`, linear down to `0` at `1000 m`; score = mean `s`. Also Acc@100, Acc@500, median `d`,
per query type K1-K7. Example: 80 m off gives `1 - 30/950 = 0.968`.

**Run.** `docker run --rm --network none --cpus 4 --memory 16g -v <test>/input:/input:ro -v <out>:/output <team>/r1-solution`
(4 cores, 16 GB, no GPU, no network, at most 1 h for about 2,000 queries, image at most 15 GB).

**Licence.** (c) OpenStreetMap contributors, ODbL 1.0 (share-alike), see `NOTICE.txt`. The domain `r1.example.org` is temporary.
"""  # noqa: E501


@dataclass
class ReleaseResult:
    out: Path
    files: dict[str, tuple[int, str]]
    leak_checked: bool
    ttl_copied_to: Path | None


def build_release(root: Path, out: Path, *, force: bool = False) -> ReleaseResult:
    """Build the package. Raises :class:`ReleaseError` on a leak, a bad source or an existing output."""
    root = root.resolve()
    out = out if out.is_absolute() else root / out
    public: dict[str, Path] = {}
    for src, dst in PUBLIC_FILES:
        path = root / src
        check_source(root, path)
        if not path.is_file():
            raise ReleaseError(f"missing source file {src}")
        public[dst] = path
    meta_src = root / METADATA_SOURCE
    check_source(root, meta_src)
    if not meta_src.is_file():
        raise ReleaseError(f"missing {METADATA_SOURCE}")

    leaks = leak_guard(root, public)
    if leaks:
        raise ReleaseError("leak guard failed (nothing built): " + "; ".join(leaks))
    leak_checked = (root / SECRET_KEY).is_file()

    expected_root = (root / DEFAULT_OUT).resolve()
    if out.exists():
        if not force:
            raise ReleaseError(f"{out} exists; pass --force to rebuild it")
        if out.resolve() != expected_root and out.resolve().parent.name != "release":
            raise ReleaseError(f"--force only replaces a directory under release/, not {out}")
        shutil.rmtree(out)
    out.mkdir(parents=True)

    files: dict[str, tuple[int, str]] = {}
    for dst, path in sorted(public.items()):
        target = out / dst
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
        files[dst] = (target.stat().st_size, sha256_file(target))

    meta = inject_facts(meta_src.read_text(encoding="utf-8"), files)
    (out / "metadata.ttl").write_text(meta, encoding="utf-8", newline="\n")
    (out / "NOTICE.txt").write_text(NOTICE, encoding="utf-8", newline="\n")
    stats = {
        "gazetteer": _count(public["gazetteer/gazetteer.jsonl"]),
        "train": _count(public["train.jsonl"]),
        "dev": _count(public["dev.jsonl"]),
        "ktypes_train": _ktypes(public["train_key.jsonl"]),
        "ktypes_dev": _ktypes(public["dev_key.jsonl"]),
    }
    (out / "README.md").write_text(render_readme(stats), encoding="utf-8", newline="\n")

    sums = sorted(
        (p.relative_to(out).as_posix(), sha256_file(p))
        for p in out.rglob("*")
        if p.is_file() and p.name != "SHA256SUMS"
    )
    (out / "SHA256SUMS").write_text("".join(f"{h}  {n}\n" for n, h in sums), encoding="utf-8", newline="\n")
    check_expected_content(out, {dst for _, dst in PUBLIC_FILES} | set(GENERATED_FILES))

    copied: Path | None = None
    secret_gaz = root / SECRET_GAZETTEER_DIR
    if secret_gaz.is_dir():
        jsonl = secret_gaz / "gazetteer.jsonl"
        if jsonl.is_file() and sha256_file(jsonl) != files["gazetteer/gazetteer.jsonl"][1]:
            print(
                f"warning: {SECRET_GAZETTEER_DIR}/gazetteer.jsonl differs from the public one; ttl not copied"
            )
        else:
            copied = secret_gaz / "gazetteer.ttl"
            shutil.copyfile(out / "gazetteer" / "gazetteer.ttl", copied)
    return ReleaseResult(out, files, leak_checked, copied)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("."))
    ap.add_argument("--out", type=Path, default=Path(DEFAULT_OUT))
    ap.add_argument("--force", action="store_true", help="replace an existing package")
    args = ap.parse_args(argv)
    try:
        res = build_release(args.root, args.out, force=args.force)
    except ReleaseError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    for name in sorted(res.files):
        size, digest = res.files[name]
        print(f"{size:>12,}  {digest[:16]}  {name}")
    for name in GENERATED_FILES:
        print(f"{(res.out / name).stat().st_size:>12,}  {'':16}  {name}")
    print(f"package: {res.out}")
    print(
        "leak guard: compared with secret/test/key.jsonl, no overlap"
        if res.leak_checked
        else "leak guard: secret/test/key.jsonl not found, nothing to compare with (rerun once it exists)"
    )
    print(
        f"gazetteer.ttl copied to {res.ttl_copied_to}"
        if res.ttl_copied_to
        else f"{SECRET_GAZETTEER_DIR}/ not found: gazetteer.ttl not copied to the test input"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
