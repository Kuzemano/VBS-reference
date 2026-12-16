# Solution image. Offline at inference: everything needed is installed here.
# Run:  docker run --rm --network none --cpus 4 --memory 16g \
#         -v <in>:/input:ro -v <out>:/output r1-solution
# Reads /input/queries.jsonl and /input/gazetteer/gazetteer.jsonl, writes /output/predictions.jsonl.
#
# Mode (Predlog section 6 runs the image without arguments): hybrid (IR + knowledge graph) by default.
#   docker build -t r1-solution .                        # Hybrid submission
#   docker build --build-arg MODE=pure -t r1-solution-pure .   # Pure-IR submission
# The mode is only the default of GEOLOC_MODE; `--mode` on the command line still overrides it.
#
# Base pinned by digest (python:3.13-slim as of 2026-12-16) so the image rebuilds identically.

# ---- stage 1: our own extraction of the same map, baked in as a backup gazetteer -------------------------
# The organisers' /input/gazetteer/gazetteer.jsonl always wins; this file is used only when theirs is missing or
# has fewer than 1,000 usable records (geoloc.predict.load_gazetteer_with_backup), so a mounting mistake does not
# score 0. It is built from the frozen PBF (SHA-256 checked) with the pinned build-time dependencies.
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS gazetteer
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONHASHSEED=0 PYTHONPATH=/build/src
WORKDIR /build
# pyosmium needs libexpat at run time (not in the slim image); this stage is thrown away, only the file is kept
RUN apt-get update && apt-get install -y --no-install-recommends libexpat1 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt requirements-dev.txt requirements.lock.txt ./
RUN grep -E '^(osmium|shapely)==' requirements-dev.txt > build-requirements.txt \
 && pip install --no-cache-dir --no-compile -r requirements.txt -r build-requirements.txt -c requirements.lock.txt
COPY src/ src/
COPY scripts/ scripts/
COPY data/macedonia-261212.osm.pbf data/macedonia-261212.osm.pbf
RUN echo "6e1bcea4fc2f0cce0d398f02fd0c62a4e8f6fce3a5a5748ef594e10681c41a78  data/macedonia-261212.osm.pbf" | sha256sum -c - \
 && mkdir -p /opt/geoloc \
 && python -m scripts.build_gazetteer --out /opt/geoloc/gazetteer.jsonl --report /tmp/gazetteer_stats.md \
 && python -c "n = sum(1 for line in open('/opt/geoloc/gazetteer.jsonl', encoding='utf-8') if line.strip()); \
print('backup gazetteer records:', n); assert n >= 1000, n" \
 && printf 'Contains data (c) OpenStreetMap contributors, ODbL 1.0, https://www.openstreetmap.org/copyright\n' > /opt/geoloc/NOTICE

# ---- stage 2: the inference image -------------------------------------------------------------------------
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
ARG MODE=hybrid
# a typo (e.g. MODE=pur) must fail the build, not silently ship a Hybrid image as the Pure-IR submission
RUN case "$MODE" in hybrid|pure|baseline) ;; *) echo "invalid MODE=$MODE (hybrid|pure|baseline)" >&2; exit 1;; esac

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONHASHSEED=0 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    GEOLOC_INPUT=/input \
    GEOLOC_OUTPUT=/output \
    GEOLOC_MODE=$MODE \
    GEOLOC_BACKUP_GAZETTEER=/opt/geoloc/gazetteer.jsonl \
    OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1

WORKDIR /app

COPY requirements.txt requirements.lock.txt ./
# The lock file pins the transitive dependencies too (joblib, threadpoolctl, ...).
RUN pip install --no-cache-dir --no-compile -r requirements.txt -c requirements.lock.txt

COPY src/ src/
COPY --from=gazetteer /opt/geoloc/ /opt/geoloc/

# Runs as root on purpose: the bind-mounted /output is owned by an arbitrary host user, and a non-root
# container user could not write to it, which would score 0.
RUN mkdir -p /output
ENTRYPOINT ["python", "-m", "geoloc.predict"]
CMD ["--input", "/input", "--output", "/output"]
