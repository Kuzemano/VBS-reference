# Reference solution image. Offline at inference: everything needed is installed here.
# Run:  docker run --rm --network none --cpus 4 --memory 16g \
#         -v <in>:/input:ro -v <out>:/output r1-solution
# Reads /input/queries.jsonl and /input/gazetteer/gazetteer.jsonl, writes /output/predictions.jsonl.
# Base pinned by digest (python:3.13-slim as of 2026-12-16) so the image rebuilds identically.
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONHASHSEED=0 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    GEOLOC_INPUT=/input \
    GEOLOC_OUTPUT=/output \
    OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1

WORKDIR /app

COPY requirements.txt requirements.lock.txt ./
# The lock file pins the transitive dependencies too (joblib, threadpoolctl, ...).
RUN pip install --no-cache-dir --no-compile -r requirements.txt -c requirements.lock.txt

COPY src/ src/

# Runs as root on purpose: the bind-mounted /output is owned by an arbitrary host user, and a non-root
# container user could not write to it, which would score 0.
RUN mkdir -p /output
ENTRYPOINT ["python", "-m", "geoloc.predict"]
CMD ["--input", "/input", "--output", "/output"]
