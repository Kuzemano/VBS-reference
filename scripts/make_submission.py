"""Zip the challenge hand-in from an explicit file list (git is not touched).

    python -m scripts.make_submission [--out submission]

Writes two zips:
  submission_public.zip        release/public/ (data for everyone), reference/, Predlog.md
  submission_code_and_results.zip  all source code, tests, Docker files, reports and the experiment log
  submission_data_teacher_only.zip  all data: the OSM .pbf (starting point), gazetteer, all query sets,
                                    real addresses, metadata (teacher only: it holds the real test addresses)
  submission_teacher_only.zip  the hidden test set: input/, key.jsonl, TEST_README.md (never the seed)
  submission_for_teacher.zip   public + teacher-only + a link to the OSM .pbf, in one zip (teacher only)

Run `python -m scripts.make_release --force` and `python -m scripts.make_test_set --force` first.
"""

import argparse
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = {
    "data": ROOT / "release" / "public",
    "reference": ROOT / "reference",
    "Predlog.md": ROOT / "Predlog.md",
}
CODE_AND_RESULTS = {
    name: ROOT / name
    for name in ("src", "scripts", "tests", "reference", "reports", "experiments", "Dockerfile",
                 ".dockerignore", "pyproject.toml", "requirements.txt", "requirements-dev.txt",
                 "requirements.lock.txt", "README.md", "CODE_WALKTHROUGH.md", "Predlog.md")
}  # fmt: skip
# Everything the teacher needs in one zip: the public package, the hidden test set and where to download the
# original OSM extract (the starting point of all data). Unzipped, it has the layout TEST_README.md describes.
FOR_TEACHER = {
    **PUBLIC,
    # the 30 MB .pbf would break the 32 MB upload limit: a note with its download link and checksums instead
    "data/source/README.md": ROOT / "data" / "SOURCE_PBF.md",
}
# All data, from the frozen OSM extract (the starting point) to every derived set. data/real/ is test-only,
# so this zip is for the teacher only.
ALL_DATA = {"data": ROOT / "data"}
TEACHER_ONLY = {
    "input": ROOT / "secret" / "test" / "input",
    "key.jsonl": ROOT / "secret" / "test" / "key.jsonl",
    "TEST_README.md": ROOT / "secret" / "test" / "TEST_README.md",
}
FOR_TEACHER.update(TEACHER_ONLY)
FORBIDDEN = ("test_seed",)  # the secret seed must never leave the machine
SKIP = ("__pycache__", ".pyc", ".tmp", ".egg-info")  # caches and leftovers are simply left out


def files_of(name, path):
    """(path inside the zip, file on disk) for a file or every file of a folder."""
    if not path.exists():
        sys.exit(f"missing: {path}")
    if path.is_file():
        return [(name, path)]
    return [
        (f"{name}/{p.relative_to(path).as_posix()}", p)
        for p in sorted(path.rglob("*"))
        if p.is_file() and not any(x in p.as_posix() for x in SKIP)
    ]


def make_zip(zip_path, parts):
    entries = [e for name, path in parts.items() for e in files_of(name, path)]
    bad = [arc for arc, _ in entries if any(f in arc for f in FORBIDDEN)]
    if bad:
        sys.exit(f"refusing to zip {bad}")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for arc, path in entries:
            z.write(path, arc)
    print(f"{zip_path.name}: {len(entries)} files, {zip_path.stat().st_size / 1e6:.1f} MB")
    for arc, _ in entries:
        print(f"  {arc}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "submission"))
    out = Path(ap.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)
    make_zip(out / "submission_public.zip", PUBLIC)
    make_zip(out / "submission_code_and_results.zip", CODE_AND_RESULTS)
    make_zip(out / "submission_data_teacher_only.zip", ALL_DATA)
    make_zip(out / "submission_teacher_only.zip", TEACHER_ONLY)
    make_zip(out / "submission_for_teacher.zip", FOR_TEACHER)


if __name__ == "__main__":
    main()
