# Reference solution image (Predlog.md section 4.1). Build from the project root:
#   docker build -f reference/Dockerfile -t r1-reference .
# Run (no network, as in the competition):
#   docker run --rm --network none --cpus 4 --memory 16g -v <in>:/input:ro -v <out>:/output r1-reference
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONHASHSEED=0
RUN pip install --no-cache-dir numpy==2.5.5
WORKDIR /app
COPY reference/geocode.py reference/score.py ./
ENTRYPOINT ["python", "geocode.py", "--input", "/input", "--output", "/output"]
