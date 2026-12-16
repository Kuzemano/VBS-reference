# Најди ја адресата: geolocating messy Skopje addresses

Turns free-text Macedonian addresses and POI queries inside the City of Skopje into `(lat, lon)` predictions,
using information retrieval over an OpenStreetMap gazetteer. The challenge spec is in `Predlog.md`, the architecture
in `IMPLEMENTATION_PLAN.md` and the work plan in `PHASES.md`.

## Setup (development)

```bash
py -3.13 -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt
.venv/Scripts/python -m pip install -e . --no-deps
.venv/Scripts/python -m pytest -q
```

## Evaluate a predictions file

```bash
python -m scripts.evaluate --pred predictions.jsonl --key key.jsonl
```

Full build, run and reproduction instructions are added as phases land (see `PHASES.md`).

## Licence and attribution

Map data © OpenStreetMap contributors, available under the Open Database License (ODbL) 1.0
(<https://opendatacommons.org/licenses/odbl/1-0/>). The source extract is `data/macedonia-261212.osm.pbf`
(Geofabrik, 2026-12-12). Every dataset derived from it in this repository (gazetteer, generated queries) is
also distributed under ODbL 1.0 with the same attribution.
