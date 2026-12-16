# Reference solution. Build from the project root:  docker build -f reference/Dockerfile -t r1-reference .
# Run:  docker run --rm --network none -v <in>:/input:ro -v <out>:/output r1-reference
FROM python:3.13-slim
WORKDIR /app
COPY reference/geocode.py .
ENTRYPOINT ["python", "geocode.py", "--input", "/input", "--output", "/output"]
